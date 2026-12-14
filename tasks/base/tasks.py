from utils import paths
from utils.command import subprocess_with_stdout
import subprocess
import sys
import os


def is_windows_terminal_available():
    """
    检查 Windows Terminal (wt.exe) 是否可用。
    """
    return subprocess_with_stdout(["where", "wt.exe"]) is not None


def execute_command_in_new_environment(command, use_windows_terminal=False):
    """
    在新的环境中执行给定的命令。
    """
    if getattr(sys, 'frozen', False):
        executable_path = paths.cli_executable_path()
        if not os.path.exists(executable_path):
            if sys.platform == "win32":
                exception = Exception(
                    f"未找到可执行文件：{os.path.basename(executable_path)}，\n"
                    "请将`小助手文件夹`加入杀毒软件排除项/白名单/信任区后，\n然后重新解压覆盖一次"
                )
            else:
                exception = Exception(f"未找到可执行文件：{executable_path}，请重新安装应用包后重试")
            raise exception
        main_script = []
        cwd = str(paths.resource_dir()) if paths.is_macos_app_bundle() else None
    else:
        executable_path = sys.executable
        main_script = ["main.py"]
        cwd = None

    command_args = [command, *paths.child_arguments()]
    popen_kwargs = {"cwd": cwd} if cwd else {}
    if sys.platform == "win32":
        if use_windows_terminal:
            # 尝试使用 Windows Terminal 执行命令
            try:
                subprocess.Popen(["wt", executable_path] + main_script + command_args, creationflags=subprocess.DETACHED_PROCESS, **popen_kwargs)
            except Exception:
                # 如果执行失败，则回退到创建新控制台的方式执行
                subprocess.Popen([executable_path] + main_script + command_args, creationflags=subprocess.CREATE_NEW_CONSOLE, **popen_kwargs)
        else:
            # 直接在新的控制台中执行命令
            subprocess.Popen([executable_path] + main_script + command_args, creationflags=subprocess.CREATE_NEW_CONSOLE, **popen_kwargs)
    else:
        subprocess.Popen([executable_path] + main_script + command_args, **popen_kwargs)


def start_task(command):
    """
    通过信号总线启动任务，在日志界面中显示输出。
    """
    from app.common.signal_bus import signalBus
    signalBus.startTaskSignal.emit(command)


def start_task_in_new_window(command):
    """
    根据当前环境，在新窗口中启动任务（旧方式）。
    """
    # 检查 Windows Terminal 的可用性
    wt_available = is_windows_terminal_available()

    # 根据条件执行命令
    execute_command_in_new_environment(command, use_windows_terminal=wt_available)
