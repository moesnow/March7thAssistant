from abc import abstractmethod
import os
import shutil
import time
import subprocess
import ctypes
from typing import Literal, Tuple, Optional
from PIL.Image import Image
from utils.logger.logger import Logger
from utils.dpi import configure_dpi_awareness


# Keep a module-level fallback for non-standard entry points that import game control
# classes directly without going through app.py or main.py.
configure_dpi_awareness()

type FrameCapture = tuple[Image, tuple[int, int, int, int], float] | Literal[False]


class GameControllerBase:
    def __init__(self, script_path: Optional[str] = None, logger: Optional[Logger] = None) -> None:
        self.script_path = os.path.normpath(script_path) if script_path and isinstance(script_path, (str, bytes, os.PathLike)) else None
        self.logger = logger

    def log_debug(self, message: str) -> None:
        """记录调试日志，如果logger不为None"""
        if self.logger is not None:
            self.logger.debug(message)

    def log_info(self, message: str) -> None:
        """记录信息日志，如果logger不为None"""
        if self.logger is not None:
            self.logger.info(message)

    def log_error(self, message: str) -> None:
        """记录错误日志，如果logger不为None"""
        if self.logger is not None:
            self.logger.error(message)

    def log_warning(self, message: str) -> None:
        """记录警告日志，如果logger不为None"""
        if self.logger is not None:
            self.logger.warning(message)

    @abstractmethod
    def start_game_process(self) -> bool:
        """启动游戏进程"""
        ...

    @abstractmethod
    def stop_game(self) -> bool:
        """终止游戏"""
        ...

    @abstractmethod
    def get_window_handle(self) -> int:
        """获取 window handle"""
        ...

    @abstractmethod
    def get_input_handler(self):  # -> InputBase
        """获取用于模拟鼠标和键盘操作的类"""
        ...

    def capture_frame(self, crop=(0, 0, 1, 1), *, prefer_frame=True) -> FrameCapture:
        """非窗口后端取帧。返回图像、裁剪位置和缩放系数，暂时无帧时返回 False。"""
        raise NotImplementedError

    @abstractmethod
    def copy(self, text: str) -> None:
        """复制文本到剪贴板"""
        ...

    @staticmethod
    def is_foreground_window(hwnd) -> bool:
        """判断目标窗口是否已经在前台且未被最小化。"""
        if not hwnd:
            return False
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return False
        user32 = windll.user32
        return bool(
            user32.IsWindow(hwnd)
            and not user32.IsIconic(hwnd)
            and user32.GetForegroundWindow() == hwnd
        )

    def switch_to_game(self) -> bool:
        """将游戏窗口切换到前台"""
        try:
            hwnd = self.get_window_handle()
            if not hwnd:
                self.log_debug("窗口未找到")
                return False
            if GameControllerBase.is_foreground_window(hwnd):
                return True
            self.set_foreground_window_with_retry(hwnd)
            self.log_debug("窗口已切换到前台")
            return True
        except Exception as e:
            self.log_error(f"激活窗口时发生错误：{e}")
            return False

    def is_game_running(self) -> bool:
        """判断游戏窗口是否已经可用。"""
        try:
            return bool(self.get_window_handle())
        except Exception:
            return False

    def get_resolution(self) -> Optional[Tuple[int, int]]:
        """检查游戏窗口的分辨率"""
        try:
            hwnd = self.get_window_handle()
            if hwnd == 0:
                self.log_debug("游戏窗口未找到")
                return None
            import win32gui  # 延迟导入，避免非 Windows 平台报错
            _, _, window_width, window_height = win32gui.GetClientRect(hwnd)
            return window_width, window_height
        except IndexError:
            self.log_debug("游戏窗口未找到")
            return None

    def shutdown(self, action: Literal['Exit', 'Loop', 'Shutdown', 'Sleep', 'Hibernate', 'Restart', 'Logoff', 'TurnOffDisplay', 'RunScript'],
                 delay: int = 60, *, on_stopped=None) -> bool:
        """
        终止游戏并在指定的延迟后执行系统操作：关机、睡眠、休眠、重启、注销。

        参数:
            action: 要执行的系统操作。
            delay: 延迟时间，单位为秒，默认为60秒。
            on_stopped: 游戏停止后、执行系统操作前的收尾回调。

        返回:
            操作成功执行返回True，否则返回False。
        """
        if self.stop_game() is False:
            return False
        if on_stopped is not None:
            on_stopped()
        if action not in ["Shutdown", "Sleep", "Hibernate", "Restart", "Logoff", "TurnOffDisplay", "RunScript"]:
            return True

        self.log_warning(f"将在{delay}秒后开始执行系统操作：{action}")
        time.sleep(delay)  # 暂停指定的秒数

        try:
            if action == 'Shutdown':
                os.system("shutdown /s /t 0")
            elif action == 'Sleep':
                # 必须先关闭休眠，否则下面的指令不会进入睡眠，而是优先休眠
                os.system("powercfg -h off")
                os.system("rundll32.exe powrprof.dll,SetSuspendState 0,1,0")
                os.system("powercfg -h on")
            elif action == 'Hibernate':
                os.system("shutdown /h")
            elif action == 'Restart':
                os.system("shutdown /r")
            elif action == 'Logoff':
                os.system("shutdown /l")
            elif action == 'TurnOffDisplay':
                HWND_BROADCAST = 0xFFFF
                WM_SYSCOMMAND = 0x0112
                SC_MONITORPOWER = 0xF170
                ctypes.windll.user32.SendMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)
            elif action == 'RunScript':
                if not self.run_script():
                    return False
            self.log_info(f"执行系统操作：{action}")
            return True
        except Exception as e:
            self.log_error(f"执行系统操作时发生错误：{action}, 错误：{e}")
            return False

    def run_script(self) -> bool:
        """运行指定的程序或脚本（支持.exe、.ps1和.bat）"""
        if not self.script_path or not isinstance(self.script_path, str) or not os.path.exists(
                self.script_path):
            self.log_warning(f"指定的路径无效或不存在：{self.script_path}")
            return False

        try:
            # 获取脚本所在目录
            script_dir = os.path.dirname(os.path.abspath(self.script_path))
            # 保存当前工作目录
            original_cwd = os.getcwd()

            try:
                # 切换到脚本所在目录
                os.chdir(script_dir)

                file_ext = os.path.splitext(self.script_path)[1].lower()
                if file_ext == '.ps1':
                    # PowerShell脚本
                    shell = shutil.which("pwsh.exe") or "powershell.exe"
                    subprocess.Popen([shell, "-ExecutionPolicy", "Bypass", "-File", self.script_path],
                                     creationflags=subprocess.CREATE_NEW_CONSOLE)
                    self.log_info(f"已启动PowerShell脚本：{self.script_path}")
                elif file_ext == '.bat':
                    # Batch脚本
                    subprocess.Popen([self.script_path], shell=True,
                                     creationflags=subprocess.CREATE_NEW_CONSOLE)
                    self.log_info(f"已启动Batch脚本：{self.script_path}")
                elif file_ext == '.exe':
                    # 可执行文件
                    subprocess.Popen([self.script_path],
                                     creationflags=subprocess.CREATE_NEW_CONSOLE)
                    self.log_info(f"已启动可执行文件：{self.script_path}")
                else:
                    self.log_warning(f"不支持的文件类型：{file_ext}")
                    return False
                return True
            finally:
                # 恢复原始工作目录
                os.chdir(original_cwd)
        except Exception as e:
            self.log_error(f"启动脚本时发生错误：{str(e)}")
            return False

    @staticmethod
    def set_foreground_window_with_retry(hwnd) -> None:
        """尝试将窗口设置为前台。

        逻辑：
        1. 校验句柄并在最小化时恢复窗口
        2. 直接尝试 SetForegroundWindow
        3. 使用 AttachThreadInput 将当前线程与前台线程挂接后重试
        """

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        # 常量
        SW_MINIMIZE = 6
        SW_RESTORE = 9
        VK_MENU = 0x12  # Alt
        KEYEVENTF_KEYUP = 0x0002

        # 基本检查
        if not hwnd:
            raise RuntimeError("Invalid window handle: 0")
        if user32.IsWindow(hwnd) == 0:
            raise RuntimeError(f"Invalid window handle: {hwnd}")

        # 如果被图标化，先还原（常见场景）
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.1)

        # 尝试直接激活
        if user32.SetForegroundWindow(hwnd):
            return

        # 尝试 BringWindowToTop + ShowWindow
        try:
            user32.BringWindowToTop(hwnd)
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.05)
            if user32.SetForegroundWindow(hwnd):
                return
        except Exception:
            # 再试下一种方法
            pass

        # 尝试 AttachThreadInput 回退（将当前线程与前台窗口线程挂接）
        fg = user32.GetForegroundWindow()
        if fg:
            try:
                fg_tid = user32.GetWindowThreadProcessId(fg, None)
                this_tid = kernel32.GetCurrentThreadId()
                # Attach 把当前线程和前台线程联接，允许切换前台
                attached = False
                if user32.AttachThreadInput(this_tid, fg_tid, True):
                    attached = True
                # 也尝试把目标窗口的线程和当前线程挂接再激活
                try:
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
                    time.sleep(0.05)
                    if user32.GetForegroundWindow() == hwnd:
                        return
                finally:
                    if attached:
                        user32.AttachThreadInput(this_tid, fg_tid, False)
            except Exception:
                pass

        # 如果都失败，抛出异常以便调用方记录或处理
        raise RuntimeError("Failed to set window foreground after multiple attempts")
