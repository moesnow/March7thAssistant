# coding:utf-8
"""X11 运行环境辅助。"""
import os
import tempfile


def ensure_xauthority_file():
    """保证 python-xlib 能读到授权文件。

    Hyprland 等 Wayland 会话的 XWayland 可能不导出 XAUTHORITY；但 python-xlib 在连接
    前仍会读取 $XAUTHORITY 或 ~/.Xauthority。没有授权要求时，空文件足以让它继续连接。
    """
    current = os.environ.get("XAUTHORITY")
    if current and os.path.isfile(current):
        return
    default = os.path.join(os.path.expanduser("~"), ".Xauthority")
    if os.path.isfile(default):
        os.environ["XAUTHORITY"] = default
        return
    runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    path = os.path.join(runtime, f"m7a-xauthority-{os.getpid()}")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.close(fd)
    except OSError:
        return
    os.environ["XAUTHORITY"] = path
